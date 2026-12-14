#include "car.h"

namespace {
#define DIM 9
#define EDIM 9
#define MEDIM 9
typedef void (*Hfun)(double *, double *, double *);

double rotational_inertia;

void set_rotational_inertia(double x){ rotational_inertia = x;}

double center_to_front;

void set_center_to_front(double x){ center_to_front = x;}

double center_to_rear;

void set_center_to_rear(double x){ center_to_rear = x;}

double stiffness_front;

void set_stiffness_front(double x){ stiffness_front = x;}

double stiffness_rear;

void set_stiffness_rear(double x){ stiffness_rear = x;}
const static double MAHA_THRESH_25 = 3.8414588206941227;
const static double MAHA_THRESH_24 = 5.991464547107981;
const static double MAHA_THRESH_30 = 3.8414588206941227;
const static double MAHA_THRESH_26 = 3.8414588206941227;
const static double MAHA_THRESH_27 = 3.8414588206941227;
const static double MAHA_THRESH_29 = 3.8414588206941227;
const static double MAHA_THRESH_28 = 3.8414588206941227;
const static double MAHA_THRESH_31 = 3.8414588206941227;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_1049965967726866449) {
   out_1049965967726866449[0] = delta_x[0] + nom_x[0];
   out_1049965967726866449[1] = delta_x[1] + nom_x[1];
   out_1049965967726866449[2] = delta_x[2] + nom_x[2];
   out_1049965967726866449[3] = delta_x[3] + nom_x[3];
   out_1049965967726866449[4] = delta_x[4] + nom_x[4];
   out_1049965967726866449[5] = delta_x[5] + nom_x[5];
   out_1049965967726866449[6] = delta_x[6] + nom_x[6];
   out_1049965967726866449[7] = delta_x[7] + nom_x[7];
   out_1049965967726866449[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_8861735235738654787) {
   out_8861735235738654787[0] = -nom_x[0] + true_x[0];
   out_8861735235738654787[1] = -nom_x[1] + true_x[1];
   out_8861735235738654787[2] = -nom_x[2] + true_x[2];
   out_8861735235738654787[3] = -nom_x[3] + true_x[3];
   out_8861735235738654787[4] = -nom_x[4] + true_x[4];
   out_8861735235738654787[5] = -nom_x[5] + true_x[5];
   out_8861735235738654787[6] = -nom_x[6] + true_x[6];
   out_8861735235738654787[7] = -nom_x[7] + true_x[7];
   out_8861735235738654787[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_5747814205291435603) {
   out_5747814205291435603[0] = 1.0;
   out_5747814205291435603[1] = 0.0;
   out_5747814205291435603[2] = 0.0;
   out_5747814205291435603[3] = 0.0;
   out_5747814205291435603[4] = 0.0;
   out_5747814205291435603[5] = 0.0;
   out_5747814205291435603[6] = 0.0;
   out_5747814205291435603[7] = 0.0;
   out_5747814205291435603[8] = 0.0;
   out_5747814205291435603[9] = 0.0;
   out_5747814205291435603[10] = 1.0;
   out_5747814205291435603[11] = 0.0;
   out_5747814205291435603[12] = 0.0;
   out_5747814205291435603[13] = 0.0;
   out_5747814205291435603[14] = 0.0;
   out_5747814205291435603[15] = 0.0;
   out_5747814205291435603[16] = 0.0;
   out_5747814205291435603[17] = 0.0;
   out_5747814205291435603[18] = 0.0;
   out_5747814205291435603[19] = 0.0;
   out_5747814205291435603[20] = 1.0;
   out_5747814205291435603[21] = 0.0;
   out_5747814205291435603[22] = 0.0;
   out_5747814205291435603[23] = 0.0;
   out_5747814205291435603[24] = 0.0;
   out_5747814205291435603[25] = 0.0;
   out_5747814205291435603[26] = 0.0;
   out_5747814205291435603[27] = 0.0;
   out_5747814205291435603[28] = 0.0;
   out_5747814205291435603[29] = 0.0;
   out_5747814205291435603[30] = 1.0;
   out_5747814205291435603[31] = 0.0;
   out_5747814205291435603[32] = 0.0;
   out_5747814205291435603[33] = 0.0;
   out_5747814205291435603[34] = 0.0;
   out_5747814205291435603[35] = 0.0;
   out_5747814205291435603[36] = 0.0;
   out_5747814205291435603[37] = 0.0;
   out_5747814205291435603[38] = 0.0;
   out_5747814205291435603[39] = 0.0;
   out_5747814205291435603[40] = 1.0;
   out_5747814205291435603[41] = 0.0;
   out_5747814205291435603[42] = 0.0;
   out_5747814205291435603[43] = 0.0;
   out_5747814205291435603[44] = 0.0;
   out_5747814205291435603[45] = 0.0;
   out_5747814205291435603[46] = 0.0;
   out_5747814205291435603[47] = 0.0;
   out_5747814205291435603[48] = 0.0;
   out_5747814205291435603[49] = 0.0;
   out_5747814205291435603[50] = 1.0;
   out_5747814205291435603[51] = 0.0;
   out_5747814205291435603[52] = 0.0;
   out_5747814205291435603[53] = 0.0;
   out_5747814205291435603[54] = 0.0;
   out_5747814205291435603[55] = 0.0;
   out_5747814205291435603[56] = 0.0;
   out_5747814205291435603[57] = 0.0;
   out_5747814205291435603[58] = 0.0;
   out_5747814205291435603[59] = 0.0;
   out_5747814205291435603[60] = 1.0;
   out_5747814205291435603[61] = 0.0;
   out_5747814205291435603[62] = 0.0;
   out_5747814205291435603[63] = 0.0;
   out_5747814205291435603[64] = 0.0;
   out_5747814205291435603[65] = 0.0;
   out_5747814205291435603[66] = 0.0;
   out_5747814205291435603[67] = 0.0;
   out_5747814205291435603[68] = 0.0;
   out_5747814205291435603[69] = 0.0;
   out_5747814205291435603[70] = 1.0;
   out_5747814205291435603[71] = 0.0;
   out_5747814205291435603[72] = 0.0;
   out_5747814205291435603[73] = 0.0;
   out_5747814205291435603[74] = 0.0;
   out_5747814205291435603[75] = 0.0;
   out_5747814205291435603[76] = 0.0;
   out_5747814205291435603[77] = 0.0;
   out_5747814205291435603[78] = 0.0;
   out_5747814205291435603[79] = 0.0;
   out_5747814205291435603[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_4211756603690686007) {
   out_4211756603690686007[0] = state[0];
   out_4211756603690686007[1] = state[1];
   out_4211756603690686007[2] = state[2];
   out_4211756603690686007[3] = state[3];
   out_4211756603690686007[4] = state[4];
   out_4211756603690686007[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_4211756603690686007[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_4211756603690686007[7] = state[7];
   out_4211756603690686007[8] = state[8];
}
void F_fun(double *state, double dt, double *out_103206343710783620) {
   out_103206343710783620[0] = 1;
   out_103206343710783620[1] = 0;
   out_103206343710783620[2] = 0;
   out_103206343710783620[3] = 0;
   out_103206343710783620[4] = 0;
   out_103206343710783620[5] = 0;
   out_103206343710783620[6] = 0;
   out_103206343710783620[7] = 0;
   out_103206343710783620[8] = 0;
   out_103206343710783620[9] = 0;
   out_103206343710783620[10] = 1;
   out_103206343710783620[11] = 0;
   out_103206343710783620[12] = 0;
   out_103206343710783620[13] = 0;
   out_103206343710783620[14] = 0;
   out_103206343710783620[15] = 0;
   out_103206343710783620[16] = 0;
   out_103206343710783620[17] = 0;
   out_103206343710783620[18] = 0;
   out_103206343710783620[19] = 0;
   out_103206343710783620[20] = 1;
   out_103206343710783620[21] = 0;
   out_103206343710783620[22] = 0;
   out_103206343710783620[23] = 0;
   out_103206343710783620[24] = 0;
   out_103206343710783620[25] = 0;
   out_103206343710783620[26] = 0;
   out_103206343710783620[27] = 0;
   out_103206343710783620[28] = 0;
   out_103206343710783620[29] = 0;
   out_103206343710783620[30] = 1;
   out_103206343710783620[31] = 0;
   out_103206343710783620[32] = 0;
   out_103206343710783620[33] = 0;
   out_103206343710783620[34] = 0;
   out_103206343710783620[35] = 0;
   out_103206343710783620[36] = 0;
   out_103206343710783620[37] = 0;
   out_103206343710783620[38] = 0;
   out_103206343710783620[39] = 0;
   out_103206343710783620[40] = 1;
   out_103206343710783620[41] = 0;
   out_103206343710783620[42] = 0;
   out_103206343710783620[43] = 0;
   out_103206343710783620[44] = 0;
   out_103206343710783620[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_103206343710783620[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_103206343710783620[47] = -dt*stiffness_front*state[0]/state[1];
   out_103206343710783620[48] = -dt*stiffness_front*state[0]/state[1];
   out_103206343710783620[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_103206343710783620[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_103206343710783620[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_103206343710783620[52] = dt*stiffness_front*state[0]/state[1];
   out_103206343710783620[53] = -9.8100000000000005*dt;
   out_103206343710783620[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_103206343710783620[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_103206343710783620[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_103206343710783620[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_103206343710783620[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_103206343710783620[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_103206343710783620[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_103206343710783620[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_103206343710783620[62] = 0;
   out_103206343710783620[63] = 0;
   out_103206343710783620[64] = 0;
   out_103206343710783620[65] = 0;
   out_103206343710783620[66] = 0;
   out_103206343710783620[67] = 0;
   out_103206343710783620[68] = 0;
   out_103206343710783620[69] = 0;
   out_103206343710783620[70] = 1;
   out_103206343710783620[71] = 0;
   out_103206343710783620[72] = 0;
   out_103206343710783620[73] = 0;
   out_103206343710783620[74] = 0;
   out_103206343710783620[75] = 0;
   out_103206343710783620[76] = 0;
   out_103206343710783620[77] = 0;
   out_103206343710783620[78] = 0;
   out_103206343710783620[79] = 0;
   out_103206343710783620[80] = 1;
}
void h_25(double *state, double *unused, double *out_4393462788177756090) {
   out_4393462788177756090[0] = state[6];
}
void H_25(double *state, double *unused, double *out_7795238043233451173) {
   out_7795238043233451173[0] = 0;
   out_7795238043233451173[1] = 0;
   out_7795238043233451173[2] = 0;
   out_7795238043233451173[3] = 0;
   out_7795238043233451173[4] = 0;
   out_7795238043233451173[5] = 0;
   out_7795238043233451173[6] = 1;
   out_7795238043233451173[7] = 0;
   out_7795238043233451173[8] = 0;
}
void h_24(double *state, double *unused, double *out_8574308173617330342) {
   out_8574308173617330342[0] = state[4];
   out_8574308173617330342[1] = state[5];
}
void H_24(double *state, double *unused, double *out_8191883347587310668) {
   out_8191883347587310668[0] = 0;
   out_8191883347587310668[1] = 0;
   out_8191883347587310668[2] = 0;
   out_8191883347587310668[3] = 0;
   out_8191883347587310668[4] = 1;
   out_8191883347587310668[5] = 0;
   out_8191883347587310668[6] = 0;
   out_8191883347587310668[7] = 0;
   out_8191883347587310668[8] = 0;
   out_8191883347587310668[9] = 0;
   out_8191883347587310668[10] = 0;
   out_8191883347587310668[11] = 0;
   out_8191883347587310668[12] = 0;
   out_8191883347587310668[13] = 0;
   out_8191883347587310668[14] = 1;
   out_8191883347587310668[15] = 0;
   out_8191883347587310668[16] = 0;
   out_8191883347587310668[17] = 0;
}
void h_30(double *state, double *unused, double *out_4118268725893250201) {
   out_4118268725893250201[0] = state[4];
}
void H_30(double *state, double *unused, double *out_5276905084726202546) {
   out_5276905084726202546[0] = 0;
   out_5276905084726202546[1] = 0;
   out_5276905084726202546[2] = 0;
   out_5276905084726202546[3] = 0;
   out_5276905084726202546[4] = 1;
   out_5276905084726202546[5] = 0;
   out_5276905084726202546[6] = 0;
   out_5276905084726202546[7] = 0;
   out_5276905084726202546[8] = 0;
}
void h_26(double *state, double *unused, double *out_9119941993554095846) {
   out_9119941993554095846[0] = state[7];
}
void H_26(double *state, double *unused, double *out_4490712073472650572) {
   out_4490712073472650572[0] = 0;
   out_4490712073472650572[1] = 0;
   out_4490712073472650572[2] = 0;
   out_4490712073472650572[3] = 0;
   out_4490712073472650572[4] = 0;
   out_4490712073472650572[5] = 0;
   out_4490712073472650572[6] = 0;
   out_4490712073472650572[7] = 1;
   out_4490712073472650572[8] = 0;
}
void h_27(double *state, double *unused, double *out_2398780185453975689) {
   out_2398780185453975689[0] = state[3];
}
void H_27(double *state, double *unused, double *out_7451668396526627457) {
   out_7451668396526627457[0] = 0;
   out_7451668396526627457[1] = 0;
   out_7451668396526627457[2] = 0;
   out_7451668396526627457[3] = 1;
   out_7451668396526627457[4] = 0;
   out_7451668396526627457[5] = 0;
   out_7451668396526627457[6] = 0;
   out_7451668396526627457[7] = 0;
   out_7451668396526627457[8] = 0;
}
void h_29(double *state, double *unused, double *out_5061778578794912636) {
   out_5061778578794912636[0] = state[1];
}
void H_29(double *state, double *unused, double *out_4766673740411810362) {
   out_4766673740411810362[0] = 0;
   out_4766673740411810362[1] = 1;
   out_4766673740411810362[2] = 0;
   out_4766673740411810362[3] = 0;
   out_4766673740411810362[4] = 0;
   out_4766673740411810362[5] = 0;
   out_4766673740411810362[6] = 0;
   out_4766673740411810362[7] = 0;
   out_4766673740411810362[8] = 0;
}
void h_28(double *state, double *unused, double *out_205625135354721962) {
   out_205625135354721962[0] = state[0];
}
void H_28(double *state, double *unused, double *out_8597671316228210680) {
   out_8597671316228210680[0] = 1;
   out_8597671316228210680[1] = 0;
   out_8597671316228210680[2] = 0;
   out_8597671316228210680[3] = 0;
   out_8597671316228210680[4] = 0;
   out_8597671316228210680[5] = 0;
   out_8597671316228210680[6] = 0;
   out_8597671316228210680[7] = 0;
   out_8597671316228210680[8] = 0;
}
void h_31(double *state, double *unused, double *out_6240342610460892306) {
   out_6240342610460892306[0] = state[8];
}
void H_31(double *state, double *unused, double *out_5116920175706002048) {
   out_5116920175706002048[0] = 0;
   out_5116920175706002048[1] = 0;
   out_5116920175706002048[2] = 0;
   out_5116920175706002048[3] = 0;
   out_5116920175706002048[4] = 0;
   out_5116920175706002048[5] = 0;
   out_5116920175706002048[6] = 0;
   out_5116920175706002048[7] = 0;
   out_5116920175706002048[8] = 1;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_25, H_25, NULL, in_z, in_R, in_ea, MAHA_THRESH_25);
}
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<2, 3, 0>(in_x, in_P, h_24, H_24, NULL, in_z, in_R, in_ea, MAHA_THRESH_24);
}
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_30, H_30, NULL, in_z, in_R, in_ea, MAHA_THRESH_30);
}
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_26, H_26, NULL, in_z, in_R, in_ea, MAHA_THRESH_26);
}
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_27, H_27, NULL, in_z, in_R, in_ea, MAHA_THRESH_27);
}
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_29, H_29, NULL, in_z, in_R, in_ea, MAHA_THRESH_29);
}
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_28, H_28, NULL, in_z, in_R, in_ea, MAHA_THRESH_28);
}
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_31, H_31, NULL, in_z, in_R, in_ea, MAHA_THRESH_31);
}
void car_err_fun(double *nom_x, double *delta_x, double *out_1049965967726866449) {
  err_fun(nom_x, delta_x, out_1049965967726866449);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_8861735235738654787) {
  inv_err_fun(nom_x, true_x, out_8861735235738654787);
}
void car_H_mod_fun(double *state, double *out_5747814205291435603) {
  H_mod_fun(state, out_5747814205291435603);
}
void car_f_fun(double *state, double dt, double *out_4211756603690686007) {
  f_fun(state,  dt, out_4211756603690686007);
}
void car_F_fun(double *state, double dt, double *out_103206343710783620) {
  F_fun(state,  dt, out_103206343710783620);
}
void car_h_25(double *state, double *unused, double *out_4393462788177756090) {
  h_25(state, unused, out_4393462788177756090);
}
void car_H_25(double *state, double *unused, double *out_7795238043233451173) {
  H_25(state, unused, out_7795238043233451173);
}
void car_h_24(double *state, double *unused, double *out_8574308173617330342) {
  h_24(state, unused, out_8574308173617330342);
}
void car_H_24(double *state, double *unused, double *out_8191883347587310668) {
  H_24(state, unused, out_8191883347587310668);
}
void car_h_30(double *state, double *unused, double *out_4118268725893250201) {
  h_30(state, unused, out_4118268725893250201);
}
void car_H_30(double *state, double *unused, double *out_5276905084726202546) {
  H_30(state, unused, out_5276905084726202546);
}
void car_h_26(double *state, double *unused, double *out_9119941993554095846) {
  h_26(state, unused, out_9119941993554095846);
}
void car_H_26(double *state, double *unused, double *out_4490712073472650572) {
  H_26(state, unused, out_4490712073472650572);
}
void car_h_27(double *state, double *unused, double *out_2398780185453975689) {
  h_27(state, unused, out_2398780185453975689);
}
void car_H_27(double *state, double *unused, double *out_7451668396526627457) {
  H_27(state, unused, out_7451668396526627457);
}
void car_h_29(double *state, double *unused, double *out_5061778578794912636) {
  h_29(state, unused, out_5061778578794912636);
}
void car_H_29(double *state, double *unused, double *out_4766673740411810362) {
  H_29(state, unused, out_4766673740411810362);
}
void car_h_28(double *state, double *unused, double *out_205625135354721962) {
  h_28(state, unused, out_205625135354721962);
}
void car_H_28(double *state, double *unused, double *out_8597671316228210680) {
  H_28(state, unused, out_8597671316228210680);
}
void car_h_31(double *state, double *unused, double *out_6240342610460892306) {
  h_31(state, unused, out_6240342610460892306);
}
void car_H_31(double *state, double *unused, double *out_5116920175706002048) {
  H_31(state, unused, out_5116920175706002048);
}
void car_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
void car_set_rotational_inertia(double x) {
  set_rotational_inertia(x);
}
void car_set_center_to_front(double x) {
  set_center_to_front(x);
}
void car_set_center_to_rear(double x) {
  set_center_to_rear(x);
}
void car_set_stiffness_front(double x) {
  set_stiffness_front(x);
}
void car_set_stiffness_rear(double x) {
  set_stiffness_rear(x);
}
}

const EKF car = {
  .name = "car",
  .kinds = { 25, 24, 30, 26, 27, 29, 28, 31 },
  .feature_kinds = {  },
  .f_fun = car_f_fun,
  .F_fun = car_F_fun,
  .err_fun = car_err_fun,
  .inv_err_fun = car_inv_err_fun,
  .H_mod_fun = car_H_mod_fun,
  .predict = car_predict,
  .hs = {
    { 25, car_h_25 },
    { 24, car_h_24 },
    { 30, car_h_30 },
    { 26, car_h_26 },
    { 27, car_h_27 },
    { 29, car_h_29 },
    { 28, car_h_28 },
    { 31, car_h_31 },
  },
  .Hs = {
    { 25, car_H_25 },
    { 24, car_H_24 },
    { 30, car_H_30 },
    { 26, car_H_26 },
    { 27, car_H_27 },
    { 29, car_H_29 },
    { 28, car_H_28 },
    { 31, car_H_31 },
  },
  .updates = {
    { 25, car_update_25 },
    { 24, car_update_24 },
    { 30, car_update_30 },
    { 26, car_update_26 },
    { 27, car_update_27 },
    { 29, car_update_29 },
    { 28, car_update_28 },
    { 31, car_update_31 },
  },
  .Hes = {
  },
  .sets = {
    { "rotational_inertia", car_set_rotational_inertia },
    { "center_to_front", car_set_center_to_front },
    { "center_to_rear", car_set_center_to_rear },
    { "stiffness_front", car_set_stiffness_front },
    { "stiffness_rear", car_set_stiffness_rear },
  },
  .extra_routines = {
  },
};

ekf_lib_init(car)
