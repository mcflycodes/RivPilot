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
void car_err_fun(double *nom_x, double *delta_x, double *out_888433147381976776);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_1588461195931174544);
void car_H_mod_fun(double *state, double *out_2611605818637265332);
void car_f_fun(double *state, double dt, double *out_6730827086579403704);
void car_F_fun(double *state, double dt, double *out_6331899133240255324);
void car_h_25(double *state, double *unused, double *out_2067902834809366992);
void car_H_25(double *state, double *unused, double *out_6641950029160049047);
void car_h_24(double *state, double *unused, double *out_7056130749410996505);
void car_H_24(double *state, double *unused, double *out_4386402410872575676);
void car_h_30(double *state, double *unused, double *out_2343096897093872881);
void car_H_30(double *state, double *unused, double *out_4888103703057885814);
void car_h_26(double *state, double *unused, double *out_4947502217902570532);
void car_H_26(double *state, double *unused, double *out_2900446710285992823);
void car_h_27(double *state, double *unused, double *out_4331138682604482154);
void car_H_27(double *state, double *unused, double *out_4337847770216384066);
void car_h_29(double *state, double *unused, double *out_469455206175980502);
void car_H_29(double *state, double *unused, double *out_2624485043346833033);
void car_h_28(double *state, double *unused, double *out_8773738155219038899);
void car_H_28(double *state, double *unused, double *out_4588115314912159284);
void car_h_31(double *state, double *unused, double *out_1569546693444655358);
void car_H_31(double *state, double *unused, double *out_6672595991037009475);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}