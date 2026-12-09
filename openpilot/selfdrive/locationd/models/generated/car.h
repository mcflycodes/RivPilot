#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_err_fun(double *nom_x, double *delta_x, double *out_7425855505784489953);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_2476002020858009482);
void car_H_mod_fun(double *state, double *out_3240042376553586754);
void car_f_fun(double *state, double dt, double *out_6933838559519580849);
void car_F_fun(double *state, double dt, double *out_767353117358786131);
void car_h_25(double *state, double *unused, double *out_5862514409261658410);
void car_H_25(double *state, double *unused, double *out_282938273435904923);
void car_h_24(double *state, double *unused, double *out_3369661290123542867);
void car_H_24(double *state, double *unused, double *out_3840863872238228059);
void car_h_30(double *state, double *unused, double *out_5587320346977152521);
void car_H_30(double *state, double *unused, double *out_4244758056691703275);
void car_h_26(double *state, double *unused, double *out_3896872512241471561);
void car_H_26(double *state, double *unused, double *out_3458565045438151301);
void car_h_27(double *state, double *unused, double *out_7719981748236337536);
void car_H_27(double *state, double *unused, double *out_2021163985507760058);
void car_h_29(double *state, double *unused, double *out_9121946206386794504);
void car_H_29(double *state, double *unused, double *out_3734526712377311091);
void car_h_28(double *state, double *unused, double *out_4041558814772124528);
void car_H_28(double *state, double *unused, double *out_1770896440811984840);
void car_h_31(double *state, double *unused, double *out_2777363067456883474);
void car_H_31(double *state, double *unused, double *out_4084773147671502777);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}