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
void car_err_fun(double *nom_x, double *delta_x, double *out_2815929738884322320);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_205167452856797280);
void car_H_mod_fun(double *state, double *out_7993801136074170991);
void car_f_fun(double *state, double dt, double *out_1246785915345283992);
void car_F_fun(double *state, double dt, double *out_7310061095678782607);
void car_h_25(double *state, double *unused, double *out_6589944632254138091);
void car_H_25(double *state, double *unused, double *out_6929962287645888948);
void car_h_24(double *state, double *unused, double *out_5322287187528038651);
void car_H_24(double *state, double *unused, double *out_6770272459097153634);
void car_h_30(double *state, double *unused, double *out_5689685401484279222);
void car_H_30(double *state, double *unused, double *out_13271946154272193);
void car_h_26(double *state, double *unused, double *out_6358017154811423248);
void car_H_26(double *state, double *unused, double *out_7775278467189606444);
void car_h_27(double *state, double *unused, double *out_72624103313742770);
void car_H_27(double *state, double *unused, double *out_2188035257954697104);
void car_h_29(double *state, double *unused, double *out_2273412111835209206);
void car_H_29(double *state, double *unused, double *out_496959398160119991);
void car_h_28(double *state, double *unused, double *out_7876503537109418405);
void car_H_28(double *state, double *unused, double *out_4585439618909410583);
void car_h_31(double *state, double *unused, double *out_373505113011605602);
void car_H_31(double *state, double *unused, double *out_6899316325768928520);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}